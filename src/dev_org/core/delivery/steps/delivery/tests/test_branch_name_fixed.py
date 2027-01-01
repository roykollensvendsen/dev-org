"""Every attempt of an issue uses the one branch the first attempt made (GIT-R2, issue #6194).

A branch's name is worked out from the issue's short name or title. If a later
attempt worked it out again after the title was edited, it would open a second
branch and a second pull request for the same issue. This test runs two
attempts through the runner's own ``deliver`` with the scripted engine, on a
real git copy with a bare origin, and edits the title between them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.test_stopped_note_posted import ISSUE, _Board, _Rig

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _git
from dev_org.model.names.branches import delivery_branch, is_delivery_branch

if TYPE_CHECKING:
    import pathlib

#: The scripted engine commits with the issue's title, so each one reads as a commit subject.
FIRST_TITLE = "docs: Show prices with two decimals"
EDITED_TITLE = "docs: Show every price in the shop with two decimals"
SOLUTION = "solutions/2783"


class _TitledBoard(_Board):
    """The board double, whose issue has a title the test edits between attempts."""

    title = FIRST_TITLE

    def read_issue(self, external_id: str) -> dict[str, object]:
        body = "Show every price with two decimals.\n\nScripted: red-first\n"
        return super().read_issue(external_id) | {"title": self.title, "body": body}


def _solution(work: pathlib.Path, branch: str, price: str) -> None:
    """Keep a finished change on ``branch`` for the scripted engine to apply."""
    _git(work, "checkout", "-q", "-b", branch, "main")
    (work / "docs" / "prices.md").write_text(f"The cart shows {price}.\n")
    _git(work, "add", ".")
    _git(work, "commit", "-q", "-m", "docs: Show prices with two decimals")
    _git(work, "checkout", "-q", "main")


def _issue_branches(work: pathlib.Path) -> dict[str, str]:
    """Every branch of the issue on origin, by name, with the commit it points at."""
    listed = _git(work, "ls-remote", "origin", "refs/heads/devorg/2783-*").splitlines()
    return {ref.removeprefix("refs/heads/"): sha for sha, ref in (line.split() for line in listed)}


@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    """One issue whose solution the scripted engine applies broken first, mended second."""
    made = _Rig(tmp_path, monkeypatch)
    made.board = _TitledBoard()
    made.gateway = made.board
    _solution(made.work, f"{SOLUTION}-broken", "49.5")
    _solution(made.work, SOLUTION, "49.50")
    return made


def _two_attempts_with_a_title_edit(rig: _Rig) -> tuple[dict[str, str], dict[str, str]]:
    """Run two attempts, editing the title between them; origin's issue branches after each."""
    engine = ScriptedEngine()
    rig.deliver(engine)
    first = _issue_branches(rig.work)
    rig.board.title = EDITED_TITLE  # type: ignore[attr-defined]
    rig.deliver(engine)
    return first, _issue_branches(rig.work)


def test_a_second_attempt_after_a_title_edit_pushes_to_the_first_branch(rig: _Rig) -> None:
    """AC1 and AC3: one branch on origin, named from the first title, carrying the second push."""
    first, second = _two_attempts_with_a_title_edit(rig)

    made = delivery_branch(ISSUE, slug=FIRST_TITLE)
    assert is_delivery_branch(made)
    assert list(first) == [made]
    assert list(second) == [made]
    assert second[made] != first[made]  # the second attempt pushed new work to it
    shown = _git(rig.work, "show", f"{second[made]}:docs/prices.md")
    assert shown == "The cart shows 49.50.\n"
    assert delivery_branch(ISSUE, slug=EDITED_TITLE) not in second


def test_only_one_pull_request_is_open_after_the_second_attempt(rig: _Rig) -> None:
    """AC2: the second attempt continues the first one's pull request and opens none."""
    _two_attempts_with_a_title_edit(rig)

    assert rig.board.prs == {delivery_branch(ISSUE, slug=FIRST_TITLE): "PR-1"}
    assert rig.board.opened == 1
