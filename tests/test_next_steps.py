"""Every answer of ``dev-org next``, line for line (issue #2699)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.entries.commands import next as next_module
from dev_org.model.board.board import BoardIssue
from dev_org.service.board.stored_board_wiring import BoardRead
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from collections.abc import Iterator

_LIMIT = 10
_NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)
_READ = "acme/shop, read 09:31 UTC"


def _issue(number: str, *labels: str, title: str = "A task", waits_on: str | None = None) -> BoardIssue:
    """An open issue with a file of its own, so no two of them overlap."""
    return BoardIssue(
        external_id=number,
        title=title,
        labels=frozenset(labels),
        body=f"## Expected files\n\n- src/shop/part_{number}.py\n",
        dependencies={waits_on: "open"} if waits_on else {},
    )


_EPIC = _issue("10", "type:epic")
_RUNNING = _issue("13", "ready", "prio:1")
_WAITING = _issue("14", "ready", "prio:3", waits_on="13")
_ASKS = _issue("15", "needs:human")
_LONG_TITLE = "The order confirmation shows the delivery date and the address it goes to"
_CHOSEN = _issue("17", "ready", "prio:2", title=_LONG_TITLE)
_LATER = _issue("18", "ready", "prio:3")
_UNRANKED = _issue("19", "ready", title="Tidy the shelf")

_EMPTY = ["nothing is ready", _READ, "", "no open issues"]
_NOTHING_READY = [
    "nothing is ready",
    _READ,
    "",
    "soonest: #14 when #13 is delivered",
    "",
    "the other 4 open issues",
    "  1 in flight   #13",
    "  1 waiting     #14 for #13",
    "  1 need you    #15",
    "  1 epic        #10 collects the others",
]
_PICKED = [
    "next is #17",
    _READ,
    "",
    "○ #17 The order confirmation shows the de…",
    "  ready, priority 2, next to be picked",
    "  why: highest priority 2 of 2 ready issues",
    "  when: at the next look, within 60s",
    "",
    "the other 5 open issues",
    "  1 in flight   #13",
    "  2 waiting     #14 for #13 #18 for its turn",
    "  1 need you    #15",
    "  1 epic        #10 collects the others",
]
_PICKED_UNRANKED = [
    "next is #19",
    _READ,
    "",
    "○ #19 Tidy the shelf",
    "  ready, next to be picked",
    "  why: the only ready issue (no priority)",
    "  when: at the next look, within 60s",
    "",
    "the other 1 open issue",
    "  1 epic        #10 collects the others",
]


@pytest.fixture
def _utc(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The machine's clock in UTC, so the printed hour is the same everywhere."""
    with monkeypatch.context() as zone:
        zone.setenv("TZ", "UTC")
        time.tzset()
        yield
    time.tzset()


@pytest.mark.usefixtures("_utc")
@pytest.mark.parametrize(
    ("board", "expected"),
    [
        pytest.param([], _EMPTY, id="empty board"),
        pytest.param([_EPIC, _RUNNING, _WAITING, _ASKS], _NOTHING_READY, id="nothing ready"),
        pytest.param([_EPIC, _RUNNING, _WAITING, _ASKS, _CHOSEN, _LATER], _PICKED, id="one chosen"),
        pytest.param([_EPIC, _UNRANKED], _PICKED_UNRANKED, id="chosen without a priority"),
    ],
)
def test_each_answer_keeps_its_lines(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    board: list[BoardIssue],
    expected: list[str],
) -> None:
    """The command prints exactly these lines, and exits 0."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("COLUMNS", "40")
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    monkeypatch.setattr(next_module, "_now", lambda: _NOW)
    monkeypatch.setattr(next_module, "_board", lambda _repo: BoardRead(board))
    monkeypatch.setattr(next_module, "_store", object)  # a log that answers; its facts come from _in_flight
    in_flight = {"13": _RUNNING} if _RUNNING in board else {}
    monkeypatch.setattr(next_module, "_in_flight", lambda _issues, _store: in_flight)

    assert cli.main(["next", "--repo", "acme/shop"]) == 0

    assert capsys.readouterr().out.splitlines() == expected


def test_the_next_steps_stay_within_complexity_ten() -> None:
    """Every function of the command is measured the way the quality report does."""
    path = Path(next_module.__file__)
    facts = PythonAdapter().read(path.parents[3], path)
    counts = {f.name: f.complexity or 0 for f in facts.functions or ()}

    assert "next_cmd" in counts
    assert {name: count for name, count in counts.items() if count > _LIMIT} == {}
