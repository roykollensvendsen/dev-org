"""A fetch is locked and retried: a lock race up to three times, else once (issues #1110, #1307)."""

from __future__ import annotations

import subprocess
import threading
import time
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.attempts import fetch_retry

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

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


def test_other_failure_is_retried_once_then_raised() -> None:
    other = "git fetch origin failed: fatal: could not read from remote repository"
    fetch = _Fetch(other, other)
    events: list[dict[str, object]] = []
    with pytest.raises(RuntimeError, match="could not read from remote"):
        fetch_retry.fetch(fetch, events.append, sleep=lambda _s: None, pause=lambda: 0.0)
    assert fetch.calls == 1 + fetch_retry.OTHER_RETRIES
    assert len(events) == fetch_retry.OTHER_RETRIES


def test_unknown_failure_from_a_fake_git_is_retried_once(tmp_path: pathlib.Path) -> None:
    (tmp_path / ".git").mkdir()
    calls: list[tuple[str, ...]] = []

    def git(*args: str) -> str:
        calls.append(args)
        if len(calls) == 1:
            message = "git fetch origin failed: something git never said before"
            raise RuntimeError(message)
        return "fetched"

    events: list[dict[str, object]] = []
    out = fetch_retry.git_fetch(git, events.append, "origin", lock=tmp_path)
    assert out == "fetched"
    assert calls == [("fetch", "origin"), ("fetch", "origin")]
    assert [e["event_type"] for e in events] == ["delivery.fetch_retried"]
    assert events[0]["payload"]["reason"] == "git fetch origin failed: something git never said before"  # type: ignore[index]


def test_fetches_into_one_clone_never_overlap(tmp_path: pathlib.Path) -> None:
    (tmp_path / ".git").mkdir()
    inside = threading.Lock()
    overlaps: list[bool] = []

    def git(*_args: str) -> str:
        overlaps.append(not inside.acquire(blocking=False))
        time.sleep(0.05)
        if not overlaps[-1]:
            inside.release()
        return ""

    threads = [
        threading.Thread(
            target=fetch_retry.git_fetch, args=(git, lambda _e: None, "origin"), kwargs={"lock": tmp_path}
        )
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert overlaps == [False] * 4


def _git_in(cwd: pathlib.Path) -> Callable[..., str]:
    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
        if done.returncode != 0:
            message = f"git {' '.join(args)} failed: {fetch_retry.failure_detail(done.stderr)}"
            raise RuntimeError(message)
        return done.stdout

    return git


def test_two_concurrent_fetches_into_a_scratch_clone_both_succeed(tmp_path: pathlib.Path) -> None:
    origin, shared = tmp_path / "origin", tmp_path / "shared"
    setup = _git_in(tmp_path)
    setup("init", "-q", "-b", "main", str(origin))
    work = _git_in(origin)
    work("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "first")
    setup("clone", "-q", str(origin), str(shared))
    for n in range(20):
        work("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", f"c{n}")
        work("tag", f"v{n}")
    errors: list[BaseException] = []

    def lane() -> None:
        try:
            fetch_retry.git_fetch(_git_in(shared), lambda _e: None, "origin", "--tags", lock=shared)
        except RuntimeError as error:
            errors.append(error)

    threads = [threading.Thread(target=lane) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert _git_in(shared)("rev-parse", "origin/main") == work("rev-parse", "main")
    assert (shared / ".git" / fetch_retry.LOCK_NAME).exists()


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
