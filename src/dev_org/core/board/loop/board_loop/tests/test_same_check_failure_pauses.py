"""Local checks failing alike for every issue pause the loop (issue #4791, DEL-R64).

A delivery whose local checks fail still opens a draft and returns its
summary, which names the failed check and its tests. Three different issues
in a row failing the same check on the same tests pause the loop, and those
attempts do not count toward the three that label an issue ``stopped``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.loop_lanes import wait_for_lanes

from dev_org.core.board.loop.board_loop import CHECKS_BROKEN_AFTER, BoardLoop
from dev_org.core.board.loop.board_loop.policy import checks_failure_of
from dev_org.core.merge.drafts import draft_body
from dev_org.model.board.board import BoardIssue
from dev_org.model.results import attempt_count

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

CHECK = "uv run pytest"
TESTS = ["tests/test_b.py::test_two", "tests/test_a.py::test_one"]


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


def _red_draft(chosen: BoardIssue, tests: list[str]) -> dict[str, object]:
    """The summary a delivery returns when its local checks failed on ``tests``."""
    return {"pr": f"9{chosen.external_id}", "draft": True, "failed_check": CHECK, "failing_tests": tests}


def _loop(deliver: Callable[[BoardIssue], object], events: list[tuple[str, dict[str, object]]]) -> BoardLoop:
    # The board shows each delivered issue's red draft as its open pull request,
    # as GitHub does. A board that never showed it would let the loop count the
    # draft as closed after a few looks and deliver the issue again, so the
    # number of deliveries would hang on how many looks a slow runner fits into
    # a cycle (14 instead of 8 in CI on 27 December, issue #5186).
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


def _paused(events: list[tuple[str, dict[str, object]]]) -> list[dict[str, object]]:
    return [payload for kind, payload in events if kind == "loop.paused"]


def test_three_issues_failing_the_same_check_and_tests_pause_the_loop() -> None:
    """Three issues in a row fail one check on the same tests: the pause names both."""
    events: list[tuple[str, dict[str, object]]] = []
    started: list[str] = []

    def deliver(chosen: BoardIssue) -> object:
        started.append(chosen.external_id)
        return _red_draft(chosen, list(TESTS))

    deliveries = _loop(deliver, events).run(max_cycles=12, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == CHECKS_BROKEN_AFTER == 3
    assert len(set(started)) == CHECKS_BROKEN_AFTER
    paused = _paused(events)
    assert len(paused) == 1
    assert paused[0]["reason"] == "checks_broken"
    assert paused[0]["check"] == CHECK
    assert paused[0]["tests"] == sorted(TESTS)
    assert CHECK in str(paused[0]["test"])


def test_attempts_that_paused_the_loop_do_not_count_toward_stopped(tmp_path: pathlib.Path) -> None:
    """Each issue in the pausing streak gets its failed attempt back in the ledger."""
    events: list[tuple[str, dict[str, object]]] = []

    def deliver(chosen: BoardIssue) -> object:
        # The delivery counts its own red draft as a failure, as it does today.
        attempt_count.record_end(tmp_path, f"GH-{chosen.external_id}", failed=True)
        return _red_draft(chosen, list(TESTS))

    def forgive(issue: str) -> None:
        attempt_count.forgive_one(tmp_path, f"GH-{issue}")

    loop = _loop(deliver, events)
    loop.forgive_attempt = forgive
    loop.run(max_cycles=12, sleep=wait_for_lanes, interval_s=60)

    assert len(_paused(events)) == 1
    assert [attempt_count.failed_since_success(tmp_path, f"GH-{n}") for n in "123"] == [0, 0, 0]


def test_different_failing_tests_on_different_issues_do_not_pause_the_loop() -> None:
    """Each issue fails the same check on its own test: nothing shows the checks broken."""
    events: list[tuple[str, dict[str, object]]] = []

    def deliver(chosen: BoardIssue) -> object:
        return _red_draft(chosen, [f"tests/test_{chosen.external_id}.py::test_own"])

    deliveries = _loop(deliver, events).run(max_cycles=8, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 8
    assert not _paused(events)


def test_a_red_verification_gives_the_summary_its_check_and_tests() -> None:
    """The delivery's summary carries what the loop compares, read from the local checks."""
    verification: dict[str, object] = {
        "results": [
            {"command": "uv run ruff check", "passed": True, "tail": []},
            {"command": CHECK, "passed": False, "tail": [f"FAILED {test} - boom" for test in TESTS]},
        ]
    }

    failure = checks_failure_of(draft_body.checks_failure(verification))

    assert failure is not None
    assert failure.check == CHECK
    assert failure.tests == tuple(sorted(TESTS))
    assert checks_failure_of({"pr": "1", "draft": False}) is None
