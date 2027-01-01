"""A red PR failing the same test the same way twice is not retried (issue #3526)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from dev_org.core.merge.ci.ci_handback import CI_EVENT, CiHandback, RedRun
from dev_org.model.board.board import BoardIssue, pick, slice_reasons
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL
from dev_org.model.results.repeated_red import REPEAT_HELD_EVENT, RepeatedRed

TEST = "tests/test_architecture.py::test_the_list_of_commands_importing_an_adapter_only_shrinks"
MESSAGE = "AssertionError: commands/new.py imports gateway.github"
LOG = f"=== short test summary info ===\nFAILED {TEST} - {MESSAGE}\n"


@dataclass
class _Board:
    """A board double whose hold labels the issue and keeps the comment."""

    issue: BoardIssue
    comments: list[tuple[str, str]] = field(default_factory=list)

    def ask(self, number: str, comment: str) -> None:
        self.issue = replace(self.issue, labels=self.issue.labels | {NEEDS_HUMAN_LABEL})
        self.comments.append((number, comment))


def _step(board: _Board, logs: list[str], events: list[str]) -> CiHandback:
    runs = iter(range(100))
    heads = iter(logs)

    def source(_issue: BoardIssue) -> RedRun:
        return RedRun(pr="3457", check="checks", run_id=str(next(runs)), head_sha="h", log=next(heads))

    return CiHandback(
        source=source,
        give_up=lambda _red: None,
        repeats=RepeatedRed(hold=board.ask),
        emit=lambda event, _payload: events.append(event),
    )


def _issue() -> BoardIssue:
    return BoardIssue(external_id="GH-3377", title="t", labels=frozenset({"ready"}), body="## Why\n")


def test_the_same_failure_twice_holds_the_issue_with_a_comment_naming_it() -> None:
    board = _Board(_issue())
    events: list[str] = []
    step = _step(board, [LOG, LOG], events)
    first = step(board.issue)
    assert first is not None
    assert first.event == CI_EVENT
    assert step(board.issue) is None
    ((number, comment),) = board.comments
    assert number == "3377"
    assert TEST in comment
    assert MESSAGE in comment
    assert NEEDS_HUMAN_LABEL in board.issue.labels
    assert events == [REPEAT_HELD_EVENT]


def test_a_changed_message_is_handed_back_again() -> None:
    board = _Board(_issue())
    step = _step(board, [LOG, LOG.replace("new.py", "other.py")], [])
    assert step(board.issue) is not None
    assert step(board.issue) is not None
    assert board.comments == []


def test_the_next_prompt_carries_the_failed_test_and_its_assertion_text() -> None:
    board = _Board(_issue())
    sent = _step(board, [LOG], [])(board.issue)
    assert sent is not None
    assert f"- `{TEST}`: {MESSAGE}" in sent.review.body


def test_two_attempts_failing_the_same_test_leave_the_issue_held_and_unpicked() -> None:
    board = _Board(_issue())
    step = _step(board, [LOG, LOG, LOG], [])
    step(board.issue)
    step(board.issue)
    assert "it needs a human decision" in slice_reasons(board.issue, [board.issue])
    assert pick([board.issue]) is None
    assert step(board.issue) is None
    assert len(board.comments) == 1
