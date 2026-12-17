"""A fetch that loses a ref-lock race is retried; any other failure is not (issue #1110)."""

from __future__ import annotations

import pytest

from dev_org.core import fetch_retry

RACE = (
    "git fetch origin failed: error: cannot lock ref 'refs/remotes/origin/main': "
    "is at 1111 but expected 2222\n ! 2222..3333 main -> origin/main (unable to update local ref)"
)


class _Fetch:
    """A fetch double that fails with the given messages in turn, then succeeds."""

    def __init__(self, *failures: str) -> None:
        self.failures = list(failures)
        self.calls = 0

    def __call__(self) -> str:
        self.calls += 1
        if self.failures:
            raise RuntimeError(self.failures.pop(0))
        return "fetched"


def _run(fetch: _Fetch) -> tuple[str, list[dict[str, object]], list[float]]:
    events: list[dict[str, object]] = []
    pauses: list[float] = []
    out = fetch_retry.fetch(fetch, events.append, sleep=pauses.append, pause=lambda: 0.7)
    return out, events, pauses


def test_lock_race_is_retried_and_passes_on_second_try() -> None:
    fetch = _Fetch(RACE)
    out, events, pauses = _run(fetch)
    assert out == "fetched"
    assert fetch.calls == 2
    assert pauses == [0.7]
    assert len(events) == 1
    assert events[0]["event_type"] == "delivery.fetch_retried"
    payload = events[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["ref"] == "refs/remotes/origin/main"
    assert payload["retry"] == 1


def test_other_failure_is_not_retried() -> None:
    fetch = _Fetch("git fetch origin failed: fatal: could not read from remote repository")
    events: list[dict[str, object]] = []
    with pytest.raises(RuntimeError, match="could not read from remote"):
        fetch_retry.fetch(fetch, events.append, sleep=lambda _s: None, pause=lambda: 0.0)
    assert fetch.calls == 1
    assert events == []


def test_race_retried_three_times_then_raised() -> None:
    fetch = _Fetch(RACE, RACE, RACE, RACE)
    events: list[dict[str, object]] = []
    with pytest.raises(RuntimeError, match="cannot lock ref"):
        fetch_retry.fetch(fetch, events.append, sleep=lambda _s: None, pause=lambda: 0.0)
    assert fetch.calls == 1 + fetch_retry.RETRIES
    assert [e["payload"]["retry"] for e in events] == [1, 2, 3]  # type: ignore[index]


@pytest.mark.parametrize(
    "message",
    [
        "error: unable to update local ref 'refs/remotes/origin/x'",
        "error: cannot lock ref 'refs/remotes/origin/x'",
        "ref refs/remotes/origin/x is at abc but expected def",
    ],
)
def test_each_race_message_is_recognised(message: str) -> None:
    assert fetch_retry.is_lock_race(message)


def test_default_pause_is_short() -> None:
    low, high = fetch_retry.PAUSE_S
    assert 0 < low < high <= 5


def test_git_fetch_passes_its_arguments_to_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch_retry, "PAUSE_S", (0.0, 0.0))
    seen: list[tuple[str, ...]] = []

    def git(*args: str) -> str:
        seen.append(args)
        if len(seen) == 1:
            raise RuntimeError(RACE)
        return ""

    events: list[dict[str, object]] = []
    fetch_retry.git_fetch(git, events.append, "origin")
    assert seen == [("fetch", "origin"), ("fetch", "origin")]
    assert len(events) == 1


TAGS_THEN_ERROR = (
    "From github.com:o/r\n"
    "error: cannot lock ref 'refs/remotes/origin/main': is at 1111 but expected 2222\n"
    + "".join(f" * [new tag]         v{n} -> v{n}\n" for n in range(40))
)


def test_failure_detail_keeps_the_error_lines_not_the_tag_tail() -> None:
    detail = fetch_retry.failure_detail(TAGS_THEN_ERROR)
    assert detail == "error: cannot lock ref 'refs/remotes/origin/main': is at 1111 but expected 2222"
    assert fetch_retry.is_lock_race(detail)


def test_failure_detail_keeps_fatal_and_rejected_lines() -> None:
    stderr = "remote: counting\n ! [rejected] main -> main (fetch first)\nfatal: the end\n"
    assert fetch_retry.failure_detail(stderr) == "! [rejected] main -> main (fetch first)\nfatal: the end"


def test_failure_detail_falls_back_to_the_tail() -> None:
    assert fetch_retry.failure_detail("  something odd  \n") == "something odd"
