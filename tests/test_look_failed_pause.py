"""A loop whose looks at the board keep failing says that it is paused (DEL-R47, issue #5677).

A failed look starts nothing, but the loop used to look alive. These tests make
the read of the board fail and check that one ``loop.paused`` names the fault,
that the first good look writes one ``loop.resumed`` and picks again, and that
an unreachable GitHub keeps its own reason.
"""

from __future__ import annotations

import re
import subprocess
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.test_board_loop import issue

from dev_org.adapters.gateway.board_read import reads
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.log.log import PAUSE_WORDS
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.service.journal.sinks.records import log_record_for

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.board.board import BoardIssue

_LOG_PAGE = Path(__file__).parents[1] / "spec" / "surfaces" / "log.md"

#: A look's answer: the fault its board read raises, or None for a read that works.
Fault = Exception | None


class _Run:
    """A loop whose board read raises the listed faults, one per look, and then works."""

    def __init__(self, *faults: Fault, deliver: Callable[[BoardIssue], object] | None = None) -> None:
        self.faults = list(faults)
        self.now = 0.0
        self.looks = 0
        self.events: list[tuple[str, dict[str, object]]] = []
        self.loop = BoardLoop(
            fetch=self._fetch,
            deliver=deliver or (lambda _issue: 0),
            on_event=lambda kind, payload: self.events.append((kind, payload)),
            clock=lambda: self.now,
        )

    def _fetch(self) -> list[BoardIssue]:
        self.looks += 1
        fault = self.faults.pop(0) if self.faults else None
        if fault is not None:
            raise fault
        number = str(self.looks)
        return [issue(number, labels=("prio:1",), body=f"## Expected files\n- src/m{number}.py\n")]

    def run(self, looks: int, *, sleep: Callable[[float], None] = lambda _s: None) -> None:
        self.loop.run(max_cycles=looks, sleep=sleep, interval_s=0)

    def named(self, kind: str) -> list[dict[str, object]]:
        return [payload for name, payload in self.events if name == kind]


def _paused_reasons(run: _Run) -> list[object]:
    return [payload["reason"] for payload in run.named("loop.paused")]


def test_failed_looks_in_a_row_write_one_pause_with_the_faults_words() -> None:
    """AC1: three failed looks write one pause, naming the first fault, and start nothing."""
    run = _Run(KeyError("number"), ValueError("bad answer"), KeyError("number"))

    run.run(3)

    assert run.named("loop.paused") == [{"reason": "look_failed", "error": "'number'", "resumes": None}]
    assert len(run.named("loop.cycle_failed")) == 3
    assert run.named("loop.picked") == []
    assert run.named("loop.resumed") == []


def test_the_first_good_look_resumes_once_and_picks_while_an_attempt_runs_on() -> None:
    """AC2: an attempt started before the fault outlives the pause, and the good look picks again."""
    release = threading.Event()
    finished: list[str] = []

    def deliver(chosen: BoardIssue) -> int:
        if chosen.external_id == "1":
            assert release.wait(timeout=10)
        finished.append(chosen.external_id)
        return 0

    run = _Run(None, ValueError("bad answer"), deliver=deliver)
    alive_after_the_good_look: list[bool] = []

    def pause(_seconds: float) -> None:
        run.now += 45.0
        if run.looks == 3:
            alive_after_the_good_look.append("1" not in finished)
            release.set()

    run.run(4, sleep=pause)

    assert _paused_reasons(run) == ["look_failed"]
    assert run.named("loop.resumed") == [{"paused_s": 45, "by": "look_went_through", "reason": "look_failed"}]
    assert alive_after_the_good_look == [True]
    assert "1" in finished  # it ended by itself, after the pause
    paused_at = [kind for kind, _ in run.events].index("loop.paused")
    assert "loop.picked" in [kind for kind, _ in run.events[paused_at:]]


def test_a_later_fault_opens_a_new_pause() -> None:
    """A pause that ended does not hide the next one."""
    run = _Run(ValueError("one"), None, ValueError("two"))

    run.run(4)

    assert [payload["error"] for payload in run.named("loop.paused")] == ["one", "two"]
    assert len(run.named("loop.resumed")) == 2


def test_a_good_look_never_ends_a_pause_another_shortage_still_holds() -> None:
    """A full disk after the failed look keeps the loop paused until the disk has room."""
    run = _Run(ValueError("bad answer"))
    shortages: list[dict[str, object] | None] = [None, {"folder": "/work"}, None]
    run.loop.disk_low = lambda: shortages.pop(0) if shortages else None
    resumed_after: list[int] = []

    run.run(3, sleep=lambda _s: resumed_after.append(len(run.named("loop.resumed"))))

    assert _paused_reasons(run) == ["look_failed", "hub_short"]
    assert resumed_after == [0, 0]
    assert [payload["by"] for payload in run.named("loop.resumed")] == ["room_back", "look_went_through"]


def _refused(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
    """GitHub answers the read with an error."""
    return subprocess.CompletedProcess(command, 1, "", "could not connect to api.github.com")


def _hangs(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
    """GitHub never answers, so the call runs past its limit."""
    raise subprocess.TimeoutExpired(command, 30)


def _read_fault(run: Callable[..., subprocess.CompletedProcess[str]]) -> DeliveryError:
    """The fault the loop's real board read raises when ``gh`` behaves as ``run``."""
    with pytest.raises(DeliveryError) as caught:
        reads.fetch_open_issues("owner/repo", run=run)
    return caught.value


@pytest.mark.parametrize("gh_run", [_refused, _hangs])
def test_an_unreadable_github_keeps_its_own_reason(
    gh_run: Callable[..., subprocess.CompletedProcess[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: the board read says GitHub was the cause, and the pause names that, not ``look_failed``."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))  # no kept copy to fall back to
    monkeypatch.setattr(reads, "gh", lambda: "/usr/bin/gh")
    run = _Run(_read_fault(gh_run), _read_fault(gh_run))

    run.run(3)

    assert _paused_reasons(run) == ["github_unreachable"]
    assert [payload["reason"] for payload in run.named("loop.resumed")] == ["github_unreachable"]


def test_a_new_kind_of_fault_is_named_in_the_same_pause() -> None:
    """GitHub coming back with another fault behind it names that fault, and one resume ends both."""
    run = _Run(DeliveryError("no answer", reason="github_unreachable"), ValueError("bad answer"))

    run.run(3)

    assert _paused_reasons(run) == ["github_unreachable", "look_failed"]
    assert len(run.named("loop.resumed")) == 1


def test_the_log_says_the_pause_in_plain_words_and_the_log_page_lists_it() -> None:
    """AC3: the log line reads as a sentence with the fault, in the words the page's code table gives."""
    run = _Run(ValueError("bad answer\nand a second line"))
    run.run(1)
    (payload,) = run.named("loop.paused")

    record = log_record_for({"event_type": "loop.paused", "payload": payload})

    assert record is not None
    assert (record.word, record.text) == ("LOOP PAUSED", "a look at the board failed: bad answer")
    page = _LOG_PAGE.read_text(encoding="utf-8")
    (row,) = re.findall(r"^\| `loop\.paused` `reason` \| (.+) \|$", page, re.MULTILINE)
    listed = dict(re.findall(r"`([a-z_]+)`: `([^`]+)`", row))
    assert listed["look_failed"] == PAUSE_WORDS["look_failed"]
    assert listed["github_unreachable"] == PAUSE_WORDS["github_unreachable"]
