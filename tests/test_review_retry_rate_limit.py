"""GitHub's burst limit makes the loop wait, never ask a person (issue #1715)."""

from __future__ import annotations

import urllib.error
from email.message import Message

from dev_org.core.merge.gate.review_retry import (
    LIMITED_EVENT,
    UNREADABLE_EVENT,
    UNREADABLE_LOOKS,
    ReviewRetry,
)
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.burst_limit import burst_wait


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="1668",
        title="the Quality tab",
        labels=frozenset({"ready", "type:delivery"}),
        has_open_pr=True,
    )


def _forbidden(retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://api.github.com/x", 403, "Forbidden", headers, None)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _loop(errors: list[Exception]) -> tuple[ReviewRetry, list[str], list[str], _Clock, list[int]]:
    held: list[str] = []
    events: list[str] = []
    reads: list[int] = []
    clock = _Clock()

    def source(_issue: BoardIssue) -> None:
        reads.append(1)
        raise errors[min(len(reads), len(errors)) - 1]

    retry = ReviewRetry(source=source, hold=lambda issue, _note: held.append(issue), clock=clock)
    return retry, held, events, clock, reads


def _look(retry: ReviewRetry, events: list[str]) -> None:
    retry.reopen([_issue()], started=set(), running=(), emit=lambda name, _payload: events.append(name))


def test_a_secondary_limit_403_waits_and_does_not_park() -> None:
    limited = _forbidden(retry_after="5")
    retry, held, events, clock, reads = _loop([limited])
    for _ in range(UNREADABLE_LOOKS * 2):
        _look(retry, events)  # within the wait: no new read
    assert reads == [1]
    assert retry.waiting["1668"] == 1000.0 + 60.0  # at least 60 s, whatever GitHub asks
    assert "burst limit" in retry.withheld["1668"]
    for _ in range(UNREADABLE_LOOKS * 2):
        clock.now += 61
        _look(retry, events)  # every read after the wait meets the limit again
    assert held == []
    assert UNREADABLE_EVENT not in events
    assert events.count(LIMITED_EVENT) == 1 + UNREADABLE_LOOKS * 2
    assert "1668" not in retry.unreadable

    plain, held, events, plain_clock, _reads = _loop([_forbidden()])
    for _ in range(UNREADABLE_LOOKS):
        _look(plain, events)  # a 403 without the signs waits too (issue #1822)
        plain_clock.now += 1000
    assert held == []
    assert events == [LIMITED_EVENT] * UNREADABLE_LOOKS + [UNREADABLE_EVENT]


def test_the_burst_signs_are_read_from_headers_body_and_the_gateways_message() -> None:
    assert burst_wait(_forbidden(retry_after="120")) == 120.0
    assert burst_wait(_forbidden()) is None
    body = "-> 403: You have exceeded a secondary rate limit. Please wait a few minutes"
    assert burst_wait(RuntimeError(f"github api GET https://api.github.com/x {body}")) == 60.0
    assert burst_wait(RuntimeError("github api GET x -> 403: Resource not accessible")) is None
    assert burst_wait(RuntimeError("github api GET x -> 404: secondary rate limit")) is None
    wrapped = RuntimeError("could not read")
    wrapped.__cause__ = _forbidden(retry_after="90")
    assert burst_wait(wrapped) == 90.0
