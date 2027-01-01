"""An unreadable PR says why, and a red ready PR goes back to its engine (issue #1593).

On 18 December PR #1573 (issue #1566) was ready with red checks for three
hours. Every look logged only that its PR "could not be read", hiding the
reader's error, and a ready PR was never handed back for a red run.
"""

from __future__ import annotations

import dataclasses

from tests.test_ci_handback import FakeGitHub

from dev_org.adapters.gateway.github_ci_handback import give_up_on, red_run_source
from dev_org.adapters.gateway.github_sent_back import asking_on
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.ci.ci_handback import CI_EVENT, CI_HEADING, CiHandback, review_or_ci
from dev_org.core.merge.gate.review_retry import UNREADABLE_EVENT, ReviewRetry, skipped_payload
from dev_org.entries.commands import work
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL

Events = list[tuple[str, dict[str, object]]]


def _issue(*, ready: bool = False) -> BoardIssue:
    return BoardIssue(
        external_id="1566",
        title="the issue PR #1573 delivers",
        labels=frozenset({"ready", "type:delivery"}),
        has_open_pr=True,
        has_ready_pr=ready,
        body="## Why\n\nNeeded.\n",
    )


def _unreadable(_issue: BoardIssue) -> None:
    msg = "gh api returned 502 Bad Gateway"
    raise RuntimeError(msg)


def _look(retry: ReviewRetry, events: Events, issue: BoardIssue | None = None) -> list[BoardIssue]:
    return retry.reopen(
        [issue or _issue()], started=set(), running=[], emit=lambda t, p: events.append((t, p))
    )


def test_the_skip_reason_names_the_readers_error() -> None:
    """The withheld reason, and the ``loop.skipped`` payload built from it, carry type and message."""
    retry = ReviewRetry(source=_unreadable)
    _look(retry, [])
    reason = str(skipped_payload(retry, _issue(), ["it already has an open PR"])["reason"])
    assert "could not be read" in reason
    assert "RuntimeError: gh api returned 502 Bad Gateway" in reason


def test_three_unreadable_looks_in_a_row_tell_a_person_once() -> None:
    """The third look writes the event once and asks for a person; later looks stay quiet."""
    github = FakeGitHub()
    retry = ReviewRetry(source=_unreadable, hold=asking_on(lambda: github))
    events: Events = []
    for _ in range(2):
        _look(retry, events)
    assert events == []
    for _ in range(3):
        _look(retry, events)
    assert [kind for kind, _ in events] == [UNREADABLE_EVENT]
    assert events[0][1]["error"] == "RuntimeError: gh api returned 502 Bad Gateway"
    assert github.labels == [("1566", NEEDS_HUMAN_LABEL)]
    assert "RuntimeError: gh api returned 502 Bad Gateway" in github.comments[0][1]


def test_a_readable_look_starts_the_count_again() -> None:
    """Two unreadable looks, one readable, then two more never reach the third in a row."""
    answers = iter([True, True, False, True, True])

    def flaky(issue: BoardIssue) -> None:
        if next(answers):
            _unreadable(issue)

    retry = ReviewRetry(source=flaky)
    events: Events = []
    for _ in range(5):
        _look(retry, events)
    assert events == []


def test_a_ready_pr_with_red_checks_goes_back_to_its_engine() -> None:
    """A ready (not draft) PR red on its head is handed back like a red draft."""
    github = FakeGitHub()  # lists PR #1343 ready ("draft": False) and red on its head
    step = CiHandback(source=red_run_source(lambda: github), give_up=give_up_on(lambda: github))
    retry = ReviewRetry(source=review_or_ci(lambda _issue: None, step))
    events: Events = []
    ready = dataclasses.replace(_issue(ready=True), external_id="1335")
    issues = retry.reopen([ready], started=set(), running=[], emit=lambda t, p: events.append((t, p)))
    assert [kind for kind, _ in events] == [CI_EVENT]
    assert CI_HEADING in issues[0].body
    assert not issues[0].has_ready_pr


def test_the_work_loop_wires_the_person_hold() -> None:
    """The real loop's review retry carries the hold that puts the issue in Needs you."""
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None, on_event=lambda *_: None)
    work.wire_steps(loop, "owner/repo")
    assert loop.review_retry is not None
    assert loop.review_retry.hold is not None
