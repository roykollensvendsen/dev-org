"""A pull request in lasting conflict gets a new attempt, not the owner (issue #4497).

Each test runs the merge pass's own placement of a PR it cannot update, with
a gateway whose conflict steps all give up, and reads what it did.
"""

from __future__ import annotations

from dev_org.core.merge.steps.merge import MergeState, PullRequest
from dev_org.core.merge.steps.merge.arm_every import ArmEvery
from dev_org.core.merge.steps.merge.conflict_restart import (
    RESTART_EVENT,
    RESTART_MARKER,
    SET_ASIDE_EVENT,
    aside_marker,
)
from dev_org.model.backlog import set_aside
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, STOPPED_LABEL

OWN = "devorg/42-fix-the-thing"


class _GivingUp:
    """A gateway whose conflict steps cannot take the PR; it writes down what it is asked."""

    def __init__(self, issue_comments: list[str] | None = None) -> None:
        self.comments: list[tuple[str, str]] = []
        self.labels: list[tuple[str, str]] = []
        self.released: list[str] = []
        self.earlier = issue_comments or []

    def resolve_conflict(self, *, pr: str) -> bool:
        del pr
        return False

    def conflict_hunks(self, *, pr: str) -> list[str]:
        del pr
        return []

    def return_to_engine(self, *, pr: str, hunks: object) -> bool:
        del pr, hunks
        return False

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del branch, head_sha
        self.released.append(pr)
        return f"partial/GH-{issue}/20261226T120000Z"

    def issue_comments(self, external_id: str) -> list[str]:
        return [*self.earlier, *(body for target, body in self.comments if target == external_id)]

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "body": "the issue text"}

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


class _Pass(ArmEvery):
    """The arming step with only what placing a refused PR needs."""

    def __init__(self, gateway: _GivingUp) -> None:
        self.state = MergeState(shadow_rounds=0)
        self.gateway = gateway
        self.ready_wanting = None
        self.last_delivered = None
        self.events: list[tuple[str, dict[str, object]]] = []

    def _record(self, kind: str, payload: dict[str, object], message: str) -> None:
        del message
        self.events.append((kind, payload))

    def place(self, branch: str) -> str:
        return self._place_refused(PullRequest(number="7", head_sha="abc", branch=branch))


def test_own_pr_in_lasting_conflict_is_closed_under_a_tag_and_its_issue_starts_again() -> None:
    gateway = _GivingUp()
    step = _Pass(gateway).place(OWN)
    tag = "partial/GH-42/20261226T120000Z"
    assert gateway.released == ["7"]
    assert tag in step
    pr_notes = [body for target, body in gateway.comments if target == "7"]
    issue_notes = [body for target, body in gateway.comments if target == "GH-42"]
    assert any(tag in body for body in pr_notes)
    assert any(tag in body and RESTART_MARKER in body for body in issue_notes)
    assert gateway.labels == []


def test_restart_is_recorded_on_the_trace() -> None:
    passing = _Pass(_GivingUp())
    passing.place(OWN)
    assert [kind for kind, _ in passing.events][-1] == RESTART_EVENT


def test_second_lasting_conflict_sets_the_issue_aside_and_never_asks_the_owner() -> None:
    gateway = _GivingUp(issue_comments=[f"earlier restart\n\n{RESTART_MARKER}"])
    passing = _Pass(gateway)
    step = passing.place(OWN)
    assert gateway.released == ["7"]
    assert ("GH-42", STOPPED_LABEL) in gateway.labels
    assert all(label != NEEDS_HUMAN_LABEL for _, label in gateway.labels)
    assert SET_ASIDE_EVENT in [kind for kind, _ in passing.events]
    assert STOPPED_LABEL in step


def test_two_lasting_conflicts_in_a_row_restart_then_set_aside() -> None:
    gateway = _GivingUp()
    _Pass(gateway).place(OWN)
    _Pass(gateway).place(OWN)
    assert gateway.released == ["7", "7"]
    assert gateway.labels == [("GH-42", STOPPED_LABEL)]


def test_a_persons_pr_is_never_closed_and_still_waits_for_a_person() -> None:
    gateway = _GivingUp()
    _Pass(gateway).place("fix/42-decimals")
    assert gateway.released == []
    assert gateway.labels == [("7", NEEDS_HUMAN_LABEL)]


def test_the_set_aside_words_match_the_groomers() -> None:
    assert SET_ASIDE_EVENT == set_aside.SET_ASIDE_EVENT
    assert aside_marker("text") == set_aside.aside_marker("text", "")
