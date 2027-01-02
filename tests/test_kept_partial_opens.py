"""Issue #3927: a kept partial whose named tests pass opens as a PR, not a split.

On 23 December the kept work of issue #3173 was whole on main, yet the issue
waited a day for a split until the supervisor opened PR #3926 by hand.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.model.backlog.backlog_groom import GroomNeed, serve_groom_needs
from dev_org.model.board.board import BoardIssue
from dev_org.model.slices.released_split import named_tests

if TYPE_CHECKING:
    from collections.abc import Sequence

TAG = "partial/GH-3173/20261223T025532Z"
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n"
    "- [ ] 1. It works, shown by tests/test_x.py::test_it_works.\n"
    "- [ ] 2. It also holds, shown by tests/test_y.py::test_it_holds.\n\n"
    "## Expected files\n\n- src/dev_org/x.py\n\n## Depends on\n\n- nothing\n"
)


class FakeKept:
    """A kept partial whose test run passes or fails as told, and records each step."""

    def __init__(self, *, passes: bool) -> None:
        self.passes = passes
        self.ran: list[tuple[str, tuple[str, ...]]] = []
        self.opened: list[str] = []

    def saved_tag(self, external_id: str) -> str:
        return TAG if external_id == "GH-3173" else ""

    def tests_pass(self, tag: str, tests: Sequence[str]) -> bool:
        self.ran.append((tag, tuple(tests)))
        return self.passes

    def open_pull_request(self, issue: BoardIssue, tag: str) -> str:
        self.opened.append(f"{issue.external_id} {tag}")
        return "https://github.com/o/r/pull/3926"


def _board() -> list[BoardIssue]:
    labels = frozenset({"ready", "type:delivery", "prio:1", "needs:split"})
    return [BoardIssue(external_id="GH-3173", title="Whole work", body=BODY, labels=labels)]


def _serve(kept: FakeKept) -> tuple[list[str], list[tuple[str, dict[str, object]]]]:
    proposed: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []

    def propose(need: GroomNeed) -> bool:
        proposed.append(need.issue.external_id)
        return True

    serve_groom_needs(_board(), GroomStep(propose, kept=kept), lambda name, data: events.append((name, data)))
    return proposed, events


def test_the_criteria_name_their_tests() -> None:
    assert named_tests(BODY) == ("tests/test_x.py::test_it_works", "tests/test_y.py::test_it_holds")


def test_a_kept_partial_is_tested_on_main_before_a_split() -> None:
    kept = FakeKept(passes=False)
    _serve(kept)
    assert kept.ran == [(TAG, ("tests/test_x.py::test_it_works", "tests/test_y.py::test_it_holds"))]


def test_a_passing_kept_partial_opens_a_pr_and_proposes_no_split() -> None:
    kept = FakeKept(passes=True)
    proposed, events = _serve(kept)
    assert proposed == []
    assert kept.opened == [f"GH-3173 {TAG}"]
    assert [name for name, _ in events] == ["split.partial_opened"]
    assert events[0][1]["tag"] == TAG
    assert events[0][1]["pull_request"] == "https://github.com/o/r/pull/3926"


def test_a_failing_kept_partial_still_gets_the_split_proposal() -> None:
    kept = FakeKept(passes=False)
    proposed, events = _serve(kept)
    assert proposed == ["GH-3173"]
    assert kept.opened == []
    assert [name for name, _ in events] == ["backlog.split_proposed"]
