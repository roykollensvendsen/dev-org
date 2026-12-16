"""A fetch that loses a ref-lock race is retried; other failures are not (issue #1110)."""

from __future__ import annotations

import pytest

from dev_org.core import fetch_retry
from dev_org.core.delivery import DeliveryError

RACE = (
    "git fetch origin failed: error: cannot lock ref 'refs/remotes/origin/main': is at 1111 but expected 2222"
)


class _Git:
    """A git runner that fails with the given messages, then succeeds."""

    def __init__(self, *failures: str) -> None:
        self.failures = list(failures)
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> str:
        self.calls.append(args)
        if self.failures:
            raise DeliveryError(self.failures.pop(0))
        return "fetched"


def _run(git: _Git, events: list[dict[str, object]], pauses: list[float]) -> str:
    return fetch_retry.fetch(git, "origin", emit=events.append, sleep=pauses.append, pause=lambda: 0.5)


def test_lock_race_is_retried_and_passes_on_second_try() -> None:
    git = _Git(RACE)
    events: list[dict[str, object]] = []
    pauses: list[float] = []
    assert _run(git, events, pauses) == "fetched"
    assert git.calls == [("fetch", "origin"), ("fetch", "origin")]
    assert pauses == [0.5]
    assert len(events) == 1
    assert events[0]["event_type"] == "delivery.fetch_retried"
    assert events[0]["ref"] == "refs/remotes/origin/main"
    assert events[0]["retry"] == 1


def test_other_fetch_failure_is_not_retried() -> None:
    git = _Git("git fetch origin failed: fatal: could not read from remote")
    events: list[dict[str, object]] = []
    pauses: list[float] = []
    with pytest.raises(DeliveryError, match="could not read from remote"):
        _run(git, events, pauses)
    assert git.calls == [("fetch", "origin")]
    assert events == []
    assert pauses == []


def test_race_gives_up_after_three_retries() -> None:
    message = "error: unable to update local ref 'refs/remotes/origin/x'"
    git = _Git(message, message, message, message)
    events: list[dict[str, object]] = []
    pauses: list[float] = []
    with pytest.raises(DeliveryError, match="unable to update local ref"):
        _run(git, events, pauses)
    assert len(git.calls) == 4
    assert [event["retry"] for event in events] == [1, 2, 3]


def test_ref_falls_back_to_fetch_arguments_when_message_is_cut() -> None:
    assert fetch_retry.raced_ref("is at 1 but expected 2", ("origin",)) == "origin"


def test_default_pause_is_short_and_random() -> None:
    git = _Git(RACE)
    pauses: list[float] = []
    fetch_retry.fetch(git, "origin", sleep=pauses.append)
    assert 0 < pauses[0] <= fetch_retry.MAX_PAUSE_S
