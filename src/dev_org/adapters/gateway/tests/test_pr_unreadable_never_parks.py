"""A 403 on a pull request read never puts its issue in Needs you (issue #1822).

On 19 December five issues carried ``needs:human`` after three 403s with no
``retry-after`` header, and their pull requests were then closed, so nothing
was left for a person to decide.
"""

from __future__ import annotations

import urllib.error
from email.message import Message

from dev_org.adapters.gateway.github_sent_back import NEEDS_HUMAN_LABEL, unasking_on
from dev_org.core.merge.gate.review_retry import (
    LIMITED_EVENT,
    MAX_WAIT,
    RELEASED_EVENT,
    UNREADABLE_EVENT,
    UNREADABLE_LOOKS,
    ReviewRetry,
)
from dev_org.model.board.board import BoardIssue

ENDPOINT = "https://api.github.com/repos/o/r/pulls/1800/reviews"


def _issue(*, open_pr: bool = True) -> BoardIssue:
    return BoardIssue(
        external_id="1801",
        title="a delivery",
        labels=frozenset({"ready", "type:delivery"}),
        has_open_pr=open_pr,
    )


def _forbidden(retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(ENDPOINT, 403, "Forbidden", headers, None)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_three_bare_403s_then_a_closed_pr_keep_the_issue_pickable() -> None:
    held: list[str] = []
    released: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []
    clock = _Clock()

    def source(_issue: BoardIssue) -> None:
        raise _forbidden()

    retry = ReviewRetry(
        source=source,
        hold=lambda issue, _note: held.append(issue),
        release=released.append,
        clock=clock,
    )
    waits: list[float] = []
    for _ in range(UNREADABLE_LOOKS):
        retry.reopen([_issue()], started=set(), running=(), emit=lambda n, p: events.append((n, p)))
        waits.append(retry.waiting["1801"] - clock.now)
        clock.now += MAX_WAIT
    assert held == []  # a 403 never parks the issue
    assert waits == [60.0, 120.0, 240.0]  # it waits with back-off and looks again
    named = [payload for name, payload in events if name == UNREADABLE_EVENT]
    assert len(named) == 1
    assert named[0]["endpoint"] == ENDPOINT
    assert named[0]["message"]
    assert named[0]["retry_after"] is None
    assert [name for name, _ in events].count(LIMITED_EVENT) == UNREADABLE_LOOKS

    closed = _issue(open_pr=False)
    seen = retry.reopen([closed], started=set(), running=(), emit=lambda n, p: events.append((n, p)))
    assert seen == [closed]
    assert "1801" not in retry.withheld
    assert retry.refusals == {}
    assert released == []  # nothing to take off: the loop never set the label


def test_the_label_the_loop_set_comes_off_once_the_pr_reads_or_closes() -> None:
    released: list[str] = []
    events: list[str] = []
    failing = [True]

    def source(_issue: BoardIssue) -> None:
        if failing[0]:
            reset = "connection reset"
            raise OSError(reset)

    retry = ReviewRetry(source=source, hold=lambda _i, _n: None, release=released.append)
    for _ in range(UNREADABLE_LOOKS):
        retry.reopen([_issue()], started=set(), running=(), emit=lambda n, _p: events.append(n))
    assert retry.held == {"1801"}
    failing[0] = False
    retry.reopen([_issue()], started=set(), running=(), emit=lambda n, _p: events.append(n))
    assert released == ["1801"]
    assert RELEASED_EVENT in events

    for _ in range(UNREADABLE_LOOKS):
        failing[0] = True
        retry.reopen([_issue()], started=set(), running=(), emit=lambda n, _p: events.append(n))
    retry.reopen([_issue(open_pr=False)], started=set(), running=(), emit=lambda n, _p: events.append(n))
    assert released == ["1801", "1801"]
    assert retry.held == set()


def test_a_retry_after_header_and_githubs_message_are_named() -> None:
    error = RuntimeError(f'github api GET {ENDPOINT} -> 403: {{"message": "You have exceeded a limit"}}')
    error.__cause__ = _forbidden(retry_after="30")
    events: list[tuple[str, dict[str, object]]] = []

    def source(_issue: BoardIssue) -> None:
        raise error

    retry = ReviewRetry(source=source, clock=_Clock())
    retry.reopen([_issue()], started=set(), running=(), emit=lambda n, p: events.append((n, p)))
    [(name, payload)] = events
    assert name == LIMITED_EVENT
    assert payload["endpoint"] == f"GET {ENDPOINT}"
    assert payload["message"] == "You have exceeded a limit"
    assert payload["retry_after"] == "30"


def test_the_wired_release_takes_off_only_needs_human() -> None:
    removed: list[tuple[str, str]] = []

    class _Board:
        def remove_issue_label(self, external_id: str, label: str) -> None:
            removed.append((external_id, label))

    unasking_on(_Board)("1801")
    assert removed == [("1801", NEEDS_HUMAN_LABEL)]
