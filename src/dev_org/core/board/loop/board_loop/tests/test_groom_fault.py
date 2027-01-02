"""A fault in a look's grooming or refill step never ends the loop (DEL-R47, issue #6863).

The board loop is handed the steps ``dev-org work`` hands it: the groom
proposer on the wiring's split steps, and the wiring's refill step. A fault
neither step catches itself is one ``loop.cycle_failed`` naming its stage, and
the next look reads the board and picks as usual. A look whose steps work
writes no such record.
"""

from __future__ import annotations

import json
import threading
import time
from typing import TYPE_CHECKING

from tests.loop_lanes import LANE_PREFIX

from dev_org.adapters.agents.groom import refill as groom_refill
from dev_org.adapters.agents.groom_proposer import GroomProposer
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue, pick
from dev_org.service.loop.loop_wiring import groom_split
from dev_org.service.loop.loop_wiring.refill_step import idle_refill_step

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from dev_org.model.backlog.refill_hotspots import Hotspot

#: The words of the fault a broken step lets out.
FAULT = "the step met a comment it did not expect"
#: How long a look waits for the last delivery's lane before reading the board anyway.
WAIT_DEADLINE_S = 10.0
#: Five criteria, one in each part of the engine's answer, which the split steps join into two parts.
CRITERIA = 5


def _body(criteria: int) -> str:
    """An issue body with ``criteria`` acceptance criteria."""
    lines = ["## Why", "", "Needed.", "", "## Acceptance criteria", ""]
    lines += [f"- [ ] {n}. Criterion {n}." for n in range(1, criteria + 1)]
    lines += ["", "## Expected files", "", "- src/x.py", "", "## Depends on", "", "- nothing", ""]
    return "\n".join(lines)


def _issue(number: str, *labels: str, criteria: int = 1) -> BoardIssue:
    """A ready delivery issue with the extra ``labels``."""
    labels_set = frozenset({"ready", "type:delivery", "prio:2", *labels})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels_set, body=_body(criteria))


def _answer() -> str:
    """The engine's split answer: one criterion in each part."""
    parts = [
        {"part": n, "criteria": [n], "title": f"Part {n}", "depends_on_parts": [n - 1] if n > 1 else []}
        for n in range(1, CRITERIA + 1)
    ]
    return "```json\n" + json.dumps({"issue": 1, "parts": parts}) + "\n```\n"


class _Comments:
    """The board surface the groom proposer reads and writes: each issue's comments."""

    def __init__(self) -> None:
        self.written: dict[str, list[str]] = {}

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.written.get(external_id, []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.written.setdefault(external_id, []).append(body)


def _wait_for_lanes() -> None:
    """Wait until the last delivery's lane has ended, or the deadline has passed."""
    deadline = time.monotonic() + WAIT_DEADLINE_S
    while time.monotonic() < deadline:
        lanes = [thread for thread in threading.enumerate() if thread.name.startswith(LANE_PREFIX)]
        if not any(thread.is_alive() for thread in lanes):
            return
        time.sleep(0.01)


def _raise(*_args: object) -> object:
    """A step part that lets out a fault of a kind no step catches itself."""
    raise LookupError(FAULT)


def _no_board() -> object:
    """The GitHub board; a refill that fails before drafting never opens it."""
    opened = "the refill opened the board"
    raise AssertionError(opened)


class _Run:
    """A loop with the real groom proposer and refill step, over a board that changes by look.

    The first look sees only an issue to split, so the look starts nothing and
    the upkeep grooms it. Every later look sees one new ready issue.
    """

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.reads = 0
        self.delivered: list[str] = []
        self.comments = _Comments()
        self.loop = BoardLoop(
            fetch=self._fetch,
            deliver=self._deliver,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
        )
        self.loop.idle_groom = GroomProposer(
            self.comments, lambda _prompt: _answer(), split=groom_split.SPLIT_STEPS
        )
        reads: tuple[Callable[[], str], Callable[[], list[Hotspot]], Callable[[], str]] = (str, list, str)
        refill = idle_refill_step(self.loop, _no_board, list, reads)  # type: ignore[arg-type]
        self.loop.select_fn = self._refilling(refill)

    @staticmethod
    def _refilling(
        refill: Callable[[list[BoardIssue], list[str]], object],
    ) -> Callable[..., BoardIssue | None]:
        """The loop's pick with the refill run in every look, as ``dev-org work`` wires it."""

        def select(issues: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
            chosen = pick(issues, **kwargs)  # type: ignore[arg-type]
            refill(issues, [])
            return chosen

        return select

    def _fetch(self) -> list[BoardIssue]:
        _wait_for_lanes()  # an issue whose lane still runs is not picked again
        self.reads += 1
        if self.reads == 1:
            return [_issue("1", "needs:split", criteria=CRITERIA)]
        return [_issue(str(self.reads))]

    def _deliver(self, issue: BoardIssue) -> int:
        self.delivered.append(issue.external_id)
        return 0

    def run(self, looks: int) -> None:
        """Run ``looks`` looks without waiting between them, and let the last lane end."""
        self.loop.run(max_cycles=looks, sleep=lambda _s: None, interval_s=0)
        _wait_for_lanes()

    def failures(self) -> list[dict[str, object]]:
        """The ``loop.cycle_failed`` records the run wrote."""
        return [payload for kind, payload in self.events if kind == "loop.cycle_failed"]


def _split_steps_break(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the split steps fail where they read an issue's newest split comment."""
    monkeypatch.setattr(groom_split, "newest_proposal", _raise)


def _refill_breaks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the refill step fail where it counts the free stock, outside its own catch."""
    monkeypatch.setattr(groom_refill, "free_ready", _raise)


def test_a_grooming_fault_in_a_look_is_one_record_named_groom_and_the_next_look_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC1: the groom raising writes one ``loop.cycle_failed`` for ``groom``, and the next look reads and picks."""
    _split_steps_break(monkeypatch)
    run = _Run()

    run.run(looks=2)

    assert run.failures() == [{"stage": "groom", "error": FAULT}]
    assert run.comments.written == {}
    assert run.reads == 2
    assert run.delivered == ["2"]


def test_a_refill_fault_in_a_look_is_one_record_and_the_next_look_picks_as_usual(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC2: the refill raising in every look writes one record a look, and each look still starts its issue."""
    _refill_breaks(monkeypatch)
    run = _Run()

    run.run(looks=3)

    assert run.failures() == [{"stage": "refill", "error": FAULT}] * 3
    assert run.reads == 3
    assert sorted(run.delivered) == ["2", "3"]


def test_a_look_whose_grooming_works_writes_no_failure_record() -> None:
    """AC3: with working steps the groom posts its split and no look writes ``loop.cycle_failed``."""
    run = _Run()

    run.run(looks=2)

    assert run.failures() == []
    assert ("backlog.split_proposed", {"external_id": "1", "title": "Issue 1"}) in run.events
    assert [len(proposals) for proposals in run.comments.written.values()] == [1]
    assert run.delivered == ["2"]
