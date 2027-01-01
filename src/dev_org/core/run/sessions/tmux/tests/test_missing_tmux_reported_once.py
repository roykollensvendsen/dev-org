"""A missing tmux is written down once and stops nothing (TMUX-R28, TMUX-R30, issue #6337).

On a hub without tmux the loop looks for it every few seconds (TMUX-R23). A
line for every look would fill the log with repeats, so one absence writes one
``tmux.missing`` record, and only a new absence after tmux came back writes
another. Every test points ``PATH`` at a folder of its own and ``TMUX_TMPDIR``
at throwaway state, so the operator's tmux server is never reached.
"""

from __future__ import annotations

import itertools
import os
import stat
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.run.sessions import tmux
from dev_org.model.board.board import BoardIssue
from dev_org.service.journal.sinks import loop_journal
from dev_org.service.loop.loop_wiring.tmux import _tmux_tick as tick

if TYPE_CHECKING:
    from pathlib import Path

Records = list[dict[str, object]]

BODY = "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n## Expected files\n\n- src/{n}.py\n\n## Depends on\n\n- nothing\n"

#: A stand-in tmux that answers its version and writes down every call it gets.
FAKE_TMUX = '#!/bin/sh\necho "$@" >> "{calls}"\necho "tmux 3.4"\n'


@pytest.fixture
def journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Records:
    """A fresh report, no tmux on the path, a throwaway socket folder, and the records the tick writes."""
    records: Records = []
    monkeypatch.setattr(tmux, "MISSING", tmux.MissingTmux())
    monkeypatch.setattr(loop_journal, "journal_trace_record", records.append)
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path / "sockets"))
    (tmp_path / "bin").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    return records


def _install_tmux(tmp_path: Path) -> Path:
    """Put the stand-in tmux on the test's own path; return the file its calls go to."""
    calls = tmp_path / "calls.txt"
    binary = tmp_path / "bin" / "tmux"
    binary.write_text(FAKE_TMUX.format(calls=calls), encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    return calls


def _missing(records: Records) -> Records:
    """Only the records that say tmux is missing."""
    return [record for record in records if record["event_type"] == tmux.TMUX_MISSING]


def _issue(number: int) -> BoardIssue:
    """One ready delivery issue on the board."""
    return BoardIssue(
        external_id=str(number),
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "prio:2", "ready"}),
        body=BODY.format(n=number),
    )


def _ten_looks() -> tuple[list[tuple[str, object]], int]:
    """Run ten looks of the loop with its real tmux tick; return what it picked and delivered, and the ticks."""
    numbers = itertools.count(100)
    events: list[tuple[str, object]] = []
    ticks: list[int] = []

    def counted_tick() -> None:
        ticks.append(1)
        tick()

    loop = BoardLoop(
        fetch=lambda: [_issue(next(numbers))],
        deliver=lambda chosen: chosen.external_id,
        on_event=lambda kind, payload: events.append((kind, payload.get("external_id"))),
        tmux_tick=counted_tick,
    )
    loop.run(max_cycles=10, sleep=lambda _s: None, interval_s=0)
    work = [event for event in events if event[0] in {"loop.picked", "loop.delivered"}]
    return work, len(ticks)


def test_ten_looks_without_tmux_write_one_record_and_still_deliver(tmp_path: Path, journal: Records) -> None:
    """Ten looks with no tmux write one ``tmux.missing``, and pick and deliver as with tmux there."""
    binary = tmp_path / "bin" / "tmux"
    _install_tmux(tmp_path)
    with_tmux, _ = _ten_looks()
    binary.unlink()

    without_tmux, ticks = _ten_looks()

    assert ticks >= 10
    assert len(_missing(journal)) == 1
    assert without_tmux == with_tmux
    assert [kind for kind, _ in without_tmux].count("loop.delivered") == 10


def test_tmux_back_and_gone_again_writes_one_more_record(tmp_path: Path, journal: Records) -> None:
    """A tmux appearing and then going missing again writes one record for the new absence."""
    for _ in range(3):
        tick()
    assert len(_missing(journal)) == 1

    _install_tmux(tmp_path)
    for _ in range(3):
        tick()
    assert len(_missing(journal)) == 1

    (tmp_path / "bin" / "tmux").unlink()
    for _ in range(3):
        tick()
    assert len(_missing(journal)) == 2


def test_the_tick_reaches_only_a_throwaway_tmux(tmp_path: Path, journal: Records) -> None:
    """The tick asks only the test's own tmux its version, and its socket folder is throwaway."""
    calls = _install_tmux(tmp_path)

    tick()

    assert os.environ["TMUX_TMPDIR"].startswith(str(tmp_path))
    assert os.environ["PATH"] == str(tmp_path / "bin")
    assert calls.read_text(encoding="utf-8").splitlines() == ["-V"]
    assert journal == []
