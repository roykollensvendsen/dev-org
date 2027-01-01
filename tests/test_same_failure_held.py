"""An issue failing the same test three times is held (issue #1560)."""

from __future__ import annotations

from dev_org.core.delivery.failures.same_failure import (
    FAILED_BEFORE_HEADING,
    HELD_EVENT,
    FailureMemory,
    remembering,
)
from dev_org.core.merge.ci.ci_handback import MAX_TURNS, CiHandback, RedRun
from dev_org.model.board.board import BoardIssue

TEST = "tests/test_documented_commands.py::test_a_documented_command_prints[dev-org-modules]"
LOG = f"FAILED {TEST} - AssertionError\n"


def _release_red(memory: FailureMemory, pr: str) -> None:
    """Drive the red-CI step through its turns until the draft is released red."""
    runs = iter(range(100))

    def source(_issue: BoardIssue) -> RedRun:
        return RedRun(pr=pr, check="tests", run_id=str(next(runs)), head_sha="abc", log=LOG)

    step = CiHandback(source=source, give_up=lambda _red: None, released=memory.record)
    issue = BoardIssue(external_id="GH-1512", title="t")
    for _ in range(MAX_TURNS + 1):
        step(issue)


def _board() -> list[BoardIssue]:
    return [BoardIssue(external_id="GH-1512", title="t", labels=frozenset({"ready"}), body="## Why\n")]


def test_two_red_releases_open_the_next_prompt_with_the_failed_test() -> None:
    memory = FailureMemory()
    _release_red(memory, "1600")
    _release_red(memory, "1601")
    holds: list[tuple[str, str]] = []
    (issue,) = remembering(_board, memory, lambda n, c: holds.append((n, c)))()
    assert issue.body.startswith(FAILED_BEFORE_HEADING)
    assert f"`{TEST}`: failed in 2 attempts" in issue.body
    assert issue.body.endswith("## Why\n")
    assert "needs:split" not in issue.labels
    assert holds == []


def test_the_same_test_in_three_attempts_holds_the_issue_for_a_split() -> None:
    memory = FailureMemory()
    for pr in ("1600", "1601", "1602"):
        _release_red(memory, pr)
    holds: list[tuple[str, str]] = []
    events: list[tuple[str, dict[str, object]]] = []
    fetch = remembering(_board, memory, lambda n, c: holds.append((n, c)), lambda e, p: events.append((e, p)))
    (issue,) = fetch()
    assert "needs:split" in issue.labels
    ((number, comment),) = holds
    assert number == "1512"
    assert TEST in comment
    assert "PR #1600, PR #1601, PR #1602" in comment
    assert events == [(HELD_EVENT, {"issue": "1512", "tests": [TEST]})]
    fetch()
    assert len(holds) == 1  # held once, not on every look
