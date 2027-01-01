"""After a merge dev-org takes its steps in the order of GIT-R24 (issue #6653).

GIT-R24: close the issue, tick the criteria, move the issue to done, post the
merged comment, clean up; ``issue.closed`` is written after step 3 (DEL-R4).
A step that fails stops the look, and the next look starts again from it.

One pull request is merged through a fake gateway, the one the loop's look
uses (``advance_checking``), and every call it gets is noted in one list.
Steps 2 and 4 are not taken by the look yet (GIT-R24 says so under "Today"),
so the order checked is that of the steps it takes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.foundation.state.created_things import REMOTE_BRANCH, CreatedThings
from dev_org.service.delivery.attempts.finish import advance_checking
from dev_org.service.delivery.attempts.steps import SeamedLook

if TYPE_CHECKING:
    import pathlib

    from dev_org.service.delivery.attempts.steps import Seams

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
ISSUE = "7"
BRANCH = "devorg/7-order"

#: The calls of one merge, in the order of GIT-R24 (steps 1, 3 and 5).
ORDER = [
    "merge",
    "record:pr.merged",
    "close",  # step 1
    "card:Done",  # step 3
    "record:issue.closed",  # written after step 3 (DEL-R4)
    "branch:deleted",  # step 5, the branch on GitHub
    "record:cleanup.done",
]


class StepFailedError(Exception):
    """The fake gateway refused one step."""


class FakeGateway:
    """The board and GitHub of one look; each call is noted, and a refused one raises."""

    def __init__(self, calls: list[str]) -> None:
        """One open issue and one pull request with green checks."""
        self.calls = calls
        self.refuse: set[str] = set()
        self.state = "OPEN"
        self.column = ""

    def _note(self, call: str) -> None:
        if call in self.refuse:
            raise StepFailedError(call)
        self.calls.append(call)

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue with its state."""
        return {"external_id": external_id, "state": self.state}

    def update_issue(self, _external_id: str, fields: dict[str, object]) -> None:
        """Close the issue (step 1)."""
        self._note("close")
        self.state = str(fields.get("state") or self.state)

    def card_column(self, _number: int) -> str:
        """The card's column."""
        return self.column

    def write_card(self, _number: int, column: str, _now: str) -> None:
        """Move the card (step 3)."""
        self._note(f"card:{column}")
        self.column = column

    def read_checks(self, _number: str) -> list[dict[str, object]]:
        """Every check green."""
        return [{"name": "tests", "conclusion": "SUCCESS"}]

    def read_pr(self, _number: str) -> dict[str, object]:
        """A complete pull request."""
        return {"isDraft": False, "labels": []}

    def branch_protection(self) -> dict[str, object]:
        """Nothing protected."""
        return {"protected_paths": []}

    def pr_files(self, _number: str) -> list[str]:
        """One ordinary file."""
        return ["src/app.py"]

    def merge_pr(self, _number: str) -> str:
        """Merge."""
        self._note("merge")
        return "abc123"

    def delete_remote_branch(self, _branch: str) -> str | None:
        """Delete the branch on GitHub (step 5)."""
        self._note("branch:deleted")
        return None


def _look(tmp_path: pathlib.Path, calls: list[str]) -> SeamedLook:
    """A look whose log writer notes each record's kind, and whose record owns the branch."""

    def emit(event_type: str, _payload: dict[str, object], **_fields: object) -> None:
        calls.append(f"record:{event_type}")

    created = CreatedThings(tmp_path)
    created.record(REMOTE_BRANCH, ISSUE, BRANCH)
    seams = cast("Seams", None)
    return SeamedLook(seams=seams, workspace=None, now=NOW, emit=emit, found=[], created=created)


def _state() -> dict[str, Any]:
    """An attempt whose pull request waits for its checks."""
    return {
        "phase": "checking",
        "pr": "41",
        "branch": BRANCH,
        "attempt": 1,
        "started_at": "2027-01-01T11:00:00+00:00",
    }


def _check(state: dict[str, Any], tmp_path: pathlib.Path, gateway: FakeGateway) -> None:
    """One look at the waiting pull request."""
    fake = cast("Any", gateway)
    advance_checking(ISSUE, state, _look(tmp_path, gateway.calls), board=fake, github=fake)


def _after_merge(calls: list[str]) -> list[str]:
    """The calls from the merge on, leaving out the checks record before it."""
    return calls[calls.index("merge") :]


def test_a_merge_takes_its_steps_in_the_order_of_git_r24(tmp_path: pathlib.Path) -> None:
    """AC1: the fake gateway sees the merge's calls in the order of GIT-R24."""
    calls: list[str] = []
    state = _state()
    _check(state, tmp_path, FakeGateway(calls))
    assert _after_merge(calls) == ORDER
    assert state["phase"] == "done"


def test_issue_closed_is_written_after_step_3_and_before_any_later_step(tmp_path: pathlib.Path) -> None:
    """AC2: ``issue.closed`` follows the close and the move to done, and comes before the clean-up."""
    calls: list[str] = []
    _check(_state(), tmp_path, FakeGateway(calls))
    closed = calls.index("record:issue.closed")
    assert calls.index("close") < closed
    assert calls.index("card:Done") < closed
    assert closed < calls.index("branch:deleted")
    assert closed < calls.index("record:cleanup.done")
    assert calls.count("record:issue.closed") == 1


@pytest.mark.parametrize("failed", ["close", "card:Done", "branch:deleted"])
def test_a_failed_step_stops_the_look_and_the_next_look_starts_from_it(
    tmp_path: pathlib.Path, failed: str
) -> None:
    """AC3: no step after the failed one runs; the next look takes it again and goes on once."""
    calls: list[str] = []
    gateway = FakeGateway(calls)
    gateway.refuse.add(failed)
    state = _state()
    with pytest.raises(StepFailedError):
        _check(state, tmp_path, gateway)
    assert _after_merge(calls) == ORDER[: ORDER.index(failed)]
    gateway.refuse.clear()
    first_look = len(calls)
    _check(state, tmp_path, gateway)
    assert calls[first_look:] == ORDER[ORDER.index(failed) :]
    assert calls.count("merge") == 1
    assert calls.count("record:issue.closed") == 1
    assert state["phase"] == "done"
