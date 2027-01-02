"""One loop cycle reads the live board once, and a rate limit waits before the next read (issue #6873)."""

from __future__ import annotations

import json
import subprocess

import pytest

from dev_org.adapters.gateway.board_read import kept_copy, read_backoff, reads
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.entries.commands import work
from dev_org.foundation.state import forms
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

#: GitHub's answer on 02.01, which names no time to wait.
_LIMITED = "GraphQL: API rate limit already exceeded for installation ID 186465155"

_ISSUES = '[{"number": 4, "title": "Four", "labels": [{"name": "type:slice"}], "body": ""}]'


class _CountingRunner:
    """A stand-in gh runner that counts the live reads of the open issues."""

    def __init__(self, stderr: str = "") -> None:
        """Answer one open issue, or fail every issue read with ``stderr`` when one is given."""
        self.stderr = stderr
        self.issue_reads = 0

    def __call__(self, command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        """One gh call: the issue list is counted, every other call answers an empty list."""
        if command[1] != "issue":
            return subprocess.CompletedProcess(command, 0, "[]", "")
        self.issue_reads += 1
        if self.stderr:
            return subprocess.CompletedProcess(command, 1, "", self.stderr)
        return subprocess.CompletedProcess(command, 0, _ISSUES, "")


class _Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        """Start at a thousand seconds."""
        self.now = 1000.0

    def __call__(self) -> float:
        """The clock's time now."""
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """The pace's clock, moved by the test."""
    fake = _Clock()
    monkeypatch.setattr(read_backoff, "clock", fake)
    return fake


def _backoffs() -> list[dict[str, object]]:
    """The payloads of the ``board.read_backoff`` records on the follow trace."""
    path = forms.config_dir() / "follow.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    records = [json.loads(line) for line in lines if line.strip()]
    return [record["payload"] for record in records if record.get("event_type") == "board.read_backoff"]


def test_one_cycle_makes_one_live_read(clock: _Clock) -> None:
    runner = _CountingRunner()

    read_backoff.new_cycle()
    # The look, the upkeep's looks again, the blockage watches and the refill all ask for the board.
    reads_in_cycle = [reads.fetch_open_issues("o/r", run=runner) for _ in range(5)]
    clock.now += 20
    reads_in_cycle.append(reads.fetch_open_issues("o/r", run=runner))
    read_backoff.new_cycle()
    reads.fetch_open_issues("o/r", run=runner)

    assert runner.issue_reads == 2
    assert all(read == reads_in_cycle[0] for read in reads_in_cycle)
    assert isinstance(reads_in_cycle[-1], reads.CompleteRead)


def test_the_running_loop_reads_the_live_board_once_a_cycle() -> None:
    runner = _CountingRunner()
    asked: list[int] = []

    def board() -> list[BoardIssue]:
        asked.append(1)
        return reads.fetch_open_issues("o/r", run=runner)

    def blockage_check() -> bool:
        board()  # an upkeep step that needs the board as well
        return False

    loop = BoardLoop(
        fetch=board, deliver=lambda _issue: None, select_fn=lambda *_a, **_k: None, on_event=lambda *_a: None
    )
    loop.blockage_check = blockage_check
    loop.cycle_begins = read_backoff.new_cycle

    loop.run(max_cycles=3, sleep=lambda _s: None, interval_s=0)

    assert len(asked) > 3
    assert runner.issue_reads == 3


def test_the_work_command_marks_each_cycle_of_its_loop() -> None:
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None)

    work.wire_steps(loop, "owner/repo")

    assert loop.cycle_begins is board_wiring.new_board_cycle
    assert board_wiring.new_board_cycle is read_backoff.new_cycle


def test_without_a_loop_cycle_each_read_is_live() -> None:
    runner = _CountingRunner()

    reads.fetch_open_issues("o/r", run=runner)
    reads.fetch_open_issues("o/r", run=runner)

    assert runner.issue_reads == 2


def test_a_long_cycle_reads_again_once_its_read_is_old(clock: _Clock) -> None:
    runner = _CountingRunner()

    read_backoff.new_cycle()
    reads.fetch_open_issues("o/r", run=runner)
    clock.now += read_backoff.MAX_SHARE_S + 1
    reads.fetch_open_issues("o/r", run=runner)

    assert runner.issue_reads == 2


def test_a_rate_limited_read_is_not_retried_within_the_wait(clock: _Clock) -> None:
    kept_copy.keep([BoardIssue(external_id="4", title="Four")])
    runner = _CountingRunner(_LIMITED)

    reads.fetch_open_issues("o/r", run=runner)
    clock.now += read_backoff.DEFAULT_WAIT_S - 1
    picked = reads.fetch_open_issues("o/r", run=runner)

    assert runner.issue_reads == 1
    assert [issue.external_id for issue in picked] == ["4"]
    assert [payload["wait_s"] for payload in _backoffs()] == [read_backoff.DEFAULT_WAIT_S]
    clock.now += 2
    reads.fetch_open_issues("o/r", run=runner)
    assert runner.issue_reads == 2


def test_the_wait_is_the_time_githubs_answer_names(clock: _Clock) -> None:
    kept_copy.keep([BoardIssue(external_id="4", title="Four")])
    runner = _CountingRunner("HTTP 403: You have exceeded a secondary rate limit. Retry-After: 120")

    reads.fetch_open_issues("o/r", run=runner)
    clock.now += 119
    reads.fetch_open_issues("o/r", run=runner)

    assert runner.issue_reads == 1
    assert [payload["wait_s"] for payload in _backoffs()] == [120.0]


def test_a_reset_moment_in_the_answer_sets_the_wait() -> None:
    assert read_backoff.wait_named("rate limit; x-ratelimit-reset: 1700000090", 1700000000.0) == 90.0


def test_a_failure_that_is_no_rate_limit_starts_no_wait(clock: _Clock) -> None:
    kept_copy.keep([BoardIssue(external_id="4", title="Four")])
    runner = _CountingRunner("HTTP 401: Bad credentials")

    reads.fetch_open_issues("o/r", run=runner)
    clock.now += 1
    reads.fetch_open_issues("o/r", run=runner)

    assert runner.issue_reads == 2
    assert _backoffs() == []
