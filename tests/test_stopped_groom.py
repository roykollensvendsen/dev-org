"""The groomer's choice for an issue that stopped after its attempts (issue #4109)."""

from __future__ import annotations

from dev_org.core.board import BoardIssue, eligible
from dev_org.core.idle_groom_round import groom_after_empty_look
from dev_org.core.stopped_groom import (
    EARLIER_HEADING,
    StoppedChoice,
    StoppedIssue,
    choose,
    rewritten_body,
    stopped_issues,
)

BODY = "## Why\n\nA coupling.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n- [ ] 2. Two.\n"


def _issue(*labels: str) -> BoardIssue:
    return BoardIssue(external_id="GH-2094", title="Cut a coupling", labels=frozenset(labels), body=BODY)


def test_a_stopped_issue_whose_criteria_are_met_on_main_closes_with_the_kept_work_named() -> None:
    """Recorded kind: the engine stopped early because nothing was missing from the branch."""
    stopped = StoppedIssue(
        issue=_issue("stopped", "ready"),
        diagnosis="engine-stops-early",
        last_report="Nothing is missing from the branch.",
        kept_work="partial/2094-1",
        evidence_on_main=("tests/test_a.py::test_one", "tests/test_b.py::test_two"),
    )
    choice = choose(stopped)
    assert choice.action == "close"
    assert "tests/test_a.py::test_one" in choice.comment
    assert "`partial/2094-1`" in choice.comment
    assert choice.remove_labels == ("stopped",)


def test_a_stopped_issue_with_unmet_criteria_is_rewritten_and_starts_from_kept_work() -> None:
    """Recorded kind: half the criteria met, the rest left; the next attempt reuses the branch."""
    stopped = StoppedIssue(
        issue=_issue("stopped", "ready"),
        diagnosis="engine-stops-early",
        last_report="Criterion 1 is done; criterion 2 needs the gateway.",
        kept_work="devorg/2094-cut-a-coupling",
        evidence_on_main=("tests/test_a.py::test_one", ""),
    )
    choice = choose(stopped)
    assert choice.action == "rewrite"
    assert choice.attempts_allowed == 1
    assert choice.start_from == "devorg/2094-cut-a-coupling"
    assert choice.add_labels == ("ready",)
    assert choice.body.startswith(BODY.rstrip())
    assert EARLIER_HEADING in choice.body
    assert "> Criterion 1 is done; criterion 2 needs the gateway." in choice.body
    assert "`engine-stops-early`" in choice.body
    # A second rewrite replaces the section rather than stacking another.
    again = rewritten_body(StoppedIssue(issue=BoardIssue("GH-2094", "t", body=choice.body), diagnosis="x"))
    assert again.count(EARLIER_HEADING) == 1


def test_a_stopped_issue_that_ran_out_of_time_is_split() -> None:
    """Recorded kind: every attempt ran out of time, so the slice is too big."""
    stopped = StoppedIssue(issue=_issue("stopped"), diagnosis="timeout", kept_work="partial/2094-3")
    choice = choose(stopped)
    assert choice.action == "split"
    assert choice.add_labels == ("needs:split",)
    assert choice.start_from == "partial/2094-3"
    assert "`partial/2094-3`" in choice.comment


def test_the_loop_never_picks_a_stopped_issue_for_a_fourth_attempt() -> None:
    issue = BoardIssue("GH-2094", "t", labels=frozenset({"type:delivery", "ready", "stopped"}), body=BODY)
    assert eligible(issue) == "it stopped after its last attempt; the groomer takes it"


def test_the_groomer_owns_only_stopped_issues() -> None:
    picked = stopped_issues([_issue("stopped"), _issue("needs:human"), _issue("ready")])
    assert [issue.labels for issue in picked] == [frozenset({"stopped"})]


class _Step:
    """A groom step that reads a recorded stop and keeps what it would write."""

    def __init__(self, stopped: StoppedIssue) -> None:
        self.stopped = stopped
        self.written: list[tuple[str, str]] = []

    def __call__(self, _need: object) -> bool:
        return False

    def read_stopped(self, _issue: BoardIssue) -> StoppedIssue:
        return self.stopped

    def write_stopped(self, issue: BoardIssue, choice: StoppedChoice) -> None:
        self.written.append((issue.external_id, choice.action))


def test_the_idle_groom_round_takes_back_a_stopped_issue() -> None:
    """The loop's idle round hands each stopped issue to the step's writer."""
    issue = _issue("stopped", "ready")
    step = _Step(StoppedIssue(issue=issue, diagnosis="engine-stops-early", kept_work="partial/2094-1"))
    events: list[tuple[str, dict[str, object]]] = []
    groom_after_empty_look([issue], step, lambda kind, data: events.append((kind, data)), lane_free=True)
    assert step.written == [("GH-2094", "rewrite")]
    assert (
        "backlog.stopped_groomed",
        {"external_id": "GH-2094", "action": "rewrite", "start_from": "partial/2094-1"},
    ) in events
